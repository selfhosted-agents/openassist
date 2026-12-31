"""The sentinel's send words are the console's: gateway/internal/policy/sendwords.go holds a tool at Ask by its name with the same three lists as
core/plugins/domain/effects.py, so neither side can call a tool a send the other would let run at Allow."""

from __future__ import annotations

import re
from pathlib import Path

from core.plugins.domain import effects

GO = Path(__file__).resolve().parents[2] / "gateway" / "internal" / "policy" / "sendwords.go"


def _go_list(name: str) -> frozenset[str]:
    found = re.search(rf'{name}\s*=\s*wordSet\("([^"]*)"\)', GO.read_text(encoding="utf-8"))
    assert found, f"{name} is not a wordSet(...) literal in {GO.name}"
    return frozenset(found.group(1).split())


def test_the_sentinels_send_change_and_run_words_are_the_consoles():
    assert _go_list("sendWords") == effects._SENDS
    assert _go_list("changeWords") == effects._CHANGES
    assert _go_list("runWords") == effects._RUNS

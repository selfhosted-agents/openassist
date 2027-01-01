"""The sentinel's send words are the console's: gateway/internal/policy/sendwords.go holds a tool at Ask by its name with the same lists and the same answers as
core/plugins/domain/effects.py, so neither side can call a tool a send the other would let run at Allow."""

from __future__ import annotations

import re
from pathlib import Path

from core.plugins.domain import effects
from core.plugins.domain.workload_spec import Direction

GO = Path(__file__).resolve().parents[2] / "gateway" / "internal" / "policy" / "sendwords.go"


def _go_list(name: str) -> frozenset[str]:
    found = re.search(rf'{name}\s*=\s*wordSet\("([^"]*)"\)', GO.read_text(encoding="utf-8"))
    assert found, f"{name} is not a wordSet(...) literal in {GO.name}"
    return frozenset(found.group(1).split())


def test_the_sentinels_words_are_the_consoles():
    assert _go_list("sendWords") == effects._SENDS
    assert _go_list("changeWords") == effects._CHANGES
    assert _go_list("runWords") == effects._RUNS
    assert _go_list("sendUnlessReadWords") == effects._SENDS_UNLESS_READ
    assert _go_list("fetchWords") == effects._READS
    assert _go_list("peopleWords") == effects._PEOPLE


def test_the_console_answers_every_case_the_sentinels_test_pins():
    """The lists agreeing does not make the rules agree: each row of sendwords_test.go's table is asked of `effects.sends` too."""
    rows = re.findall(r'\{"(\w+)", "(read|write|send)", (true|false)\}', GO.with_name("sendwords_test.go").read_text(encoding="utf-8"))
    assert {"create_message", "add_comment", "update_post", "draft_gmail_message", "dm_user", "get_text"} <= {name for name, _, _ in rows}
    wrong = [(name, how, want) for name, how, want in rows if effects.sends(name, Direction(how)) is not (want == "true")]
    assert wrong == []

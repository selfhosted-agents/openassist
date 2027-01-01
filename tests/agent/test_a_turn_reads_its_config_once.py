"""A scripted turn opens a bounded number of files: each config file once, not once per call.

One scripted turn used to open about 250 files, the routing, policy-overlay and model-cache files fifty times each (`core.util.jsonstate`
reads them through a cache keyed on stat). The ceiling is what keeps a new reader from walking back to that.
"""

from __future__ import annotations

import pytest

from core.agent.turn import AgentLoop
from core.types import Caps, Context, Task
from core.util import jsonstate
from tests.agent.test_loop import ScriptedClient, allow_all, brain, drive, turn  # noqa: F401
from tests.opens import aged, assert_under, counting_opens

pytestmark = pytest.mark.usefixtures("host_lane")

#: The most files one scripted turn (a model call, a tool call, a model call) may open, shipped skills and the clock's zone file included.
TURN_CEILING = 40
#: The most times any one config file may be opened in that turn: it was fifty-three.
PER_FILE_CEILING = 2


def test_a_scripted_turn_opens_each_config_file_once_and_stays_under_the_ceiling(brain, tmp_path, monkeypatch):
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    client = ScriptedClient(turn("", ("call_1", "memory_search", {"query": "tyre pressure"})), turn("Your tyre pressure was 62 psi."))
    adapter = AgentLoop(brain, client=client)
    aged(monkeypatch)
    jsonstate.forget_all()

    with counting_opens() as opened:
        events = drive(adapter, Task(prompt="what was my tyre pressure", ns="memory"), Context(), Caps())

    assert [(e.kind, e.tool) for e in events] == [("model_call", None), ("tool_call", "memory_search"), ("model_call", None)]
    assert "62 psi" in adapter.last_output
    assert_under(opened, total=TURN_CEILING, per_file=PER_FILE_CEILING)

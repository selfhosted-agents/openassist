"""What a plain "hi" sends for plugins as it is: the plugins it runs."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

import pytest

from core.agent.turn import AgentLoop
from core.agent.context import persona
from core.plugins.adapters import checked
from core.plugins.adapters.policystore import PolicyStore
from core.plugins.domain import entryspec, origin
from core.plugins.domain.settings import Settings
from core.tools import discovery
from core.tools import mcp as mcptools
from tests.plugins import shipped_store
from core.types import Caps, Context, Task
from tests.agent.test_loop import ScriptedClient, brain, drive, turn  # noqa: F401
from tests.plugins.labfile import EXAMPLE

FIXTURES = Path(__file__).resolve().parent / "fixtures"
LIVE = FIXTURES / "plugin-lists.json"
SNAPSHOT = FIXTURES / "hi-request.json"
#: THE CEILING on what a fresh "hi" sends, at the estimator's rate: the persona and the registry's tools
#: (`FIXED_PROMPT_TOKENS`), `tool_search` with the catalogue, and the folder pins.
HI_TOKENS = 3237


class _NoBroker:
    """Nothing is started: offering tools reads the store and never a room."""

    def __getattr__(self, name):
        raise AssertionError(f"a room was asked for ({name}) while only offering tools")


def _attach(direct: frozenset[str] = frozenset()) -> mcptools.Attached:
    live = json.loads(LIVE.read_text(encoding="utf-8"))["plugins"]
    with tempfile.TemporaryDirectory() as scratch:
        store = PolicyStore(Path(scratch))
        for name, tools in live.items():
            listed = checked.load(lab=EXAMPLE)[name]
            spec, shown = entryspec.propose(listed.entry, listed.source_digest, tools, shipped_store.CLOSURE, listed.entry.tier, origin.of(f"checked:{name}"))
            settings = Settings.from_dict({"tools": {effect.name: effect.default.value for effect in shown}, "tier_override": None,
                                           "runtime": None, "files": shipped_store.FOLDERS.get(name, [])})
            store.install(spec, tools, settings, rev=None)
        attached = mcptools.attach(store=store, broker=_NoBroker(), direct=direct)
        attached.defer([], window=200_000)
        return attached


def sent() -> list[dict]:
    """The plugin tool specs a fresh "hi" sends with the plugins installed, `tool_search` first."""
    return _attach().specs


def snapshot_of(specs: list[dict]) -> dict:
    return {"tools": [[spec["function"]["name"], discovery.schema_tokens([spec])] for spec in specs], "tokens": discovery.schema_tokens(specs)}


@pytest.fixture(scope="module")
def offered() -> list[dict]:
    return sent()


def test_a_hi_sends_the_plugin_tools_of_the_snapshot_and_nothing_else(offered):
    want = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    got = snapshot_of(offered)
    assert got == {"tools": want["tools"], "tokens": want["tokens"]}, f'a plain hi now sends {got}'


def test_a_hi_pins_the_folder_plugins_list_search_and_read_and_nothing_else(offered):
    assert [spec["function"]["name"] for spec in offered] == [discovery.SEARCH, "mcp__filesystem__list_directory", "mcp__filesystem__search_files",
                                                               "mcp__filesystem__read_text_file"]


def test_everything_a_plain_hi_sends_fits_the_ceiling(offered):
    tokens = persona.FIXED_PROMPT_TOKENS + discovery.schema_tokens(offered)
    assert tokens <= HI_TOKENS, f"a plain hi sends {tokens} tokens, over the {HI_TOKENS} ceiling: {snapshot_of(offered)}"


def test_a_space_naming_github_does_not_send_its_whole_server():
    held = _attach(direct=frozenset({"checked:github"}))
    names = [spec["function"]["name"] for spec in held.specs]
    assert held.space_plugins == frozenset() and not any(name.startswith("mcp__github__") for name in names), names
    assert discovery.schema_tokens(held.specs) == json.loads(SNAPSHOT.read_text(encoding="utf-8"))["tokens"], "the same request as with no space"


#: What a wrapping endpoint stored for "hi" when its CLI asked the model again (`tests/runs/test_markup.py` holds the shape).
RETRIED = ("Hey! How's it going? What can I help you with today?\n\nHi! 👋 Ready to help. What can I do for you?\n\n"
           "(Note: There's no previous response to retry, so this is a fresh start.)")


@pytest.mark.usefixtures("host_lane")
@pytest.mark.parametrize("reply", ["Hey! How's it going? What can I help you with today?", RETRIED])
def test_a_plain_hi_is_one_model_call_and_one_greeting(brain, reply):  # noqa: F811
    client = ScriptedClient(turn(reply), turn("A second answer nobody asked for."))
    adapter = AgentLoop(brain, client=client)
    drive(adapter, Task(prompt="hi", ns="memory"), Context(), Caps())
    assert len(client.seen) == 1, f"a plain hi made {len(client.seen)} model calls"
    assert adapter.last_output == "Hey! How's it going? What can I help you with today?"
    assert "retry" not in str(adapter.messages[-1]["content"]), "the history the model reads next holds no note about a retry"


if __name__ == "__main__" and sys.argv[1:] == ["--write"]:
    now = snapshot_of(sent())
    SNAPSHOT.write_text("\n".join([
        "{", ' "from": "every connector tool a fresh \\"hi\\" sends with two connectors installed (`plugin-lists.json`, filesystem given a folder), in order, at '
        '`discovery.schema_tokens`. Written by `python -m tests.tools.test_hi_budget --write`.",', ' "tools": [',
        ",\n".join(f"  {json.dumps(row)}" for row in now["tools"]), " ],", f' "tokens": {now["tokens"]}', "}", ""]), encoding="utf-8")

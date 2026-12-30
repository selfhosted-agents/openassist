"""Identity — a regression where the persona described the wrong thing."""

from __future__ import annotations


from pathlib import Path

import pytest

from core.agent.context import persona as persona_mod
from tests.doubles import fresh_db


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    conn = fresh_db(tmp_path / "openassist.db")
    yield conn
    conn.close()


# ------------------------------------------------------ the bug, asserted directly --


# ------------------------------------------------ derived, so it cannot go stale --


def test_capabilities_degrade_rather_than_raise(monkeypatch):
    """This is assembled on the hot path of a chat turn."""
    from core.plugins import connectors as connectors_mod

    def boom(*_a, **_k):
        raise RuntimeError("no")

    monkeypatch.setattr(connectors_mod, "connected_summary", boom)
    caps = persona_mod.capabilities(None)          # no connection at all
    assert caps == {"connectors": []}
    assert persona_mod.render(None)


# ------------------------------------------------------------- both channels agree --


def test_the_local_adapter_leads_with_identity_not_tool_discipline():
    from core.agent import turn as adapter_loop
    from core.types import Context, Task

    # The loop prompt claims no identity, no model and no place: the persona does.
    assert "You are a careful local assistant" not in adapter_loop.SYSTEM_PROMPT

    adapter = adapter_loop.AgentLoop.__new__(adapter_loop.AgentLoop)
    adapter.prior = []
    messages = adapter._initial_messages(
        Task(prompt="hi", ns="work"),
        Context(trace_id="t", parent_span_id=None, cwd=".",
                system_prompt="You are Ada — the persona."),
    )
    system = messages[0]["content"]
    assert messages[0]["role"] == "system"
    assert system.index("You are Ada") < system.index(adapter_loop.SYSTEM_PROMPT[:30]), (
        "tool discipline is being stated before identity")


def test_a_blank_name_for_the_person_never_becomes_the_owner(db, monkeypatch):
    monkeypatch.delenv("OPENASSIST_OWNER", raising=False)
    assert persona_mod.owner_name(None) == "the user"
    assert persona_mod.owner_name(db) == "the user"
    for rendered in (persona_mod.render(None), persona_mod.system_prompt(db), persona_mod.system_prompt(db, background=True),
                     persona_mod.identity()):
        assert "the owner" not in rendered.lower()
    assert 'as "you"' in " ".join(persona_mod.identity().split())
    assert "the user's own assistant" in persona_mod.system_prompt(db)
    assert "the owner" not in persona_mod.ONBOARDING_NOTE.lower()


# ------------------------------------------------------------- how much ----


def test_a_spoken_turn_is_capped_whatever_the_dial_says():
    """A reader skims a paragraph in a second; a listener sits through it."""
    for setting in persona_mod.VERBOSITIES:
        spoken = persona_mod.style_block(setting, spoken=True)
        assert "spoken aloud" in spoken and "two short sentences" in spoken
        assert spoken == persona_mod.style_block("brief", spoken=True), (
            f"the {setting} setting changed what a spoken answer is allowed to be")


def _route(slug: str, model: str):
    from core.inference import router
    from core.types import TaskSpec

    return router.route(TaskSpec(goal="x", raw="x"),
                        policy=router.Policy(chat_model=(slug, model)))


#: Long model names a route can put in the turn line: the route's own model name rides in
#: the prompt, so the budget is measured with these, not one short hardcoded model.
#: `gemini-3-flash-preview` is a hosted model and `example-chat-30b` a made-up long name,
#: `claude-haiku-4-5-20251001` is a dated Anthropic id (the shape `core/cost/metering.py`
#: resolves), and the first two are the routes the test measured before. Each is measured
#: on every catalog provider, since the provider's name and address ride the same line.
_BUDGET_MODELS = ("gpt-oss-120b", "qwen2.5:7b-instruct", "gemini-3-flash-preview",
                  "example-chat-30b", "claude-haiku-4-5-20251001")


# -------------------------------------------------- the three edits of step 3 ----


def test_the_irreversible_rule_tells_the_model_to_make_the_call():
    doc = " ".join(persona_mod.system_prompt(None).split())
    rule = " ".join(persona_mod.IRREVERSIBLE_RULE.split())
    assert rule in doc
    for words in ("make the call", "call the tool", "the system pauses it",
                  "shows the user the exact action", "Do not ask in prose first"):
        assert words in rule, words


def _fixed_prompt(db, monkeypatch, *, offered=None, background: bool = False) -> int:
    import json

    from core.agent import prompt as loopprompt
    from core.agent import specs as toolspecs
    from core.agent import toolbox as tools_mod
    from core.plugins import connectors as connectors_mod
    from core.compaction.domain import units
    from core.config.compaction import CHARS_PER_TOKEN
    from core.security import admission

    monkeypatch.setattr(connectors_mod, "status_of", lambda slug: {"connected": True})
    monkeypatch.setenv("OPENASSIST_SANDBOX_DRIVER", "compose")
    # every call also carries `recall_output` (`core/agent/context_ops.py::_offered`)
    specs = [*tools_mod.offered_specs(offered), toolspecs.RECALL_SPEC]
    schema_tokens = len(json.dumps(specs)) // CHARS_PER_TOKEN

    def measured(slug: str, model: str) -> int:
        persona = persona_mod.system_prompt(db, route=_route(slug, model), background=background)
        system = f"{persona}\n\n{loopprompt.SYSTEM_PROMPT}"
        return units.estimate_tokens([{"role": "system", "content": system}]) + schema_tokens

    slugs = [row["slug"] for row in admission.catalog()]
    assert "custom" in slugs and "anthropic" in slugs, slugs
    return max(measured(slug, model) for slug in slugs for model in _BUDGET_MODELS)


#: THE HEADROOM A CHAT TURN KEEPS UNDER THE BUDGET. A guard, not a target: a schema that
#: grows fails here, loudly, rather than being trimmed to fit (dropping `spawn`'s `required`
#: list was that trim once).
HEADROOM_TOKENS = 40


def test_a_report_the_user_asks_for_is_steered_to_save_report():
    """A model asked "Build me an HTML report of this chat" was written with bash, outside the chat's folders, so no report
    was saved. The chat's identity names `save_report` for a report, and its description says never through the shell."""
    from core.agent import specs as specs_mod

    assert "save_report" in persona_mod.identity()
    spec = next(s for s in specs_mod.TOOL_SPECS if s["function"]["name"] == "save_report")["function"]["description"]
    assert "report" in spec and "never via bash" in spec, spec


def test_a_plugin_the_user_asks_for_is_pointed_at_the_plugins_page():
    """A model asked to install an MCP plugin, the model ran npm in the shell, which has no network, for 72 s, then fetched a
    package that does not exist. A plugin is added on the Plugins page; the identity says so."""
    said = persona_mod.identity()
    assert "Connectors page" in said and "never" in said.split("Connectors page")[1][:40], said


def test_the_fixed_prompt_fits_its_budget_on_a_chat_turn(db, monkeypatch):
    """Every model call carries the persona, the loop's own line and the tool schemas."""
    from core.agent import toolbox as tools_mod

    # A PLAIN CHAT TURN: `heavy` rides only a turn the owner asked in Heavy (`spawn._offered_by_role`), so it costs the fixed prompt nothing.
    offered = frozenset(tools_mod.tool_names()) - {"heavy"}
    assert "spawn" in offered
    spawn = next(s for s in tools_mod.TOOL_SPECS if s["function"]["name"] == "spawn")
    assert spawn["function"]["parameters"].get("required") == ["task", "title"], (
        "spawn's schema lost `required: [task, title]` — a weaker model then omits the "
        "task; restore it and raise the budget rather than trimming the schema to fit")
    fixed = _fixed_prompt(db, monkeypatch, offered=offered)
    headroom = persona_mod.FIXED_PROMPT_TOKENS - fixed
    assert headroom >= HEADROOM_TOKENS, (
        f"a chat turn's persona + tool schemas is {fixed} of "
        f"{persona_mod.FIXED_PROMPT_TOKENS} tokens, {headroom} of headroom where "
        f"{HEADROOM_TOKENS} is the floor")


# ----------------------------------------------------------- PERSONA.md, and the owner setting


def test_persona_note_is_capped_and_says_so_when_cut(db):
    from tests.doubles import write_note

    long_line = "x" * 40
    body = "\n".join(long_line for _ in range(100))   # well past the persona cap
    write_note("PERSONA.md", body)
    note = persona_mod.persona_note()
    assert len(note.encode("utf-8")) <= persona_mod.persona_bytes() + 100
    assert f"first {persona_mod.persona_bytes()} bytes" in note
    assert "cut at a line boundary" in note
    # Whole lines only — no line is sliced mid-way through.
    for line in note.splitlines()[:-1]:
        assert line == long_line or line.startswith("(first")


def test_with_persona_note_splices_it_right_after_the_identity_sentence(db):
    from tests.doubles import write_note

    write_note("PERSONA.md", "Call me Ada. Keep answers short.")
    rendered = persona_mod.render(db, name="Ada", owner="Robin")
    spliced = persona_mod.with_persona_note(rendered)
    lines = spliced.splitlines()
    assert lines[0].startswith("You are Ada, Robin's own assistant")
    assert lines[1] == "Call me Ada. Keep answers short."
    # Nothing else moved: nothing added, nothing dropped.
    assert spliced.replace(lines[1] + "\n", "", 1) == rendered


def test_owner_setting_beats_the_environment_variable(db, monkeypatch):
    from core.settings import store as settings_mod

    monkeypatch.setenv("OPENASSIST_OWNER", "Alex")
    settings_mod.set_value(db, "assistant.owner", "Petra")
    assert persona_mod.owner_name(db) == "Petra"
    assert "Petra" in persona_mod.system_prompt(db)
    assert "Alex" not in persona_mod.system_prompt(db)


def test_an_unknown_verbosity_falls_back_and_never_raises():
    """A stale or hand-edited verbosity value renders the default style instead of failing the turn."""
    for stale in ("chatty-mcchatface", None, ""):
        assert persona_mod.style_block(stale) == persona_mod.style_block("conversational")


def test_the_fixed_prompt_fits_its_budget_on_a_background_task(db, monkeypatch):
    """A background task's persona and withheld-tool schemas stay under the budget and under a chat turn's."""
    from core.agent import toolbox as tools_mod
    from core.agent.subagents import tasks as subagents

    every = frozenset(tools_mod.tool_names())
    offered = every - subagents.WITHHELD
    assert "spawn" not in offered and "memory_write" not in offered
    fixed = _fixed_prompt(db, monkeypatch, offered=offered, background=True)
    assert fixed < persona_mod.FIXED_PROMPT_TOKENS
    assert fixed < _fixed_prompt(db, monkeypatch, offered=every)


# ------------------------------------------------------------- the byte-exact golden ----

#: THE FIXED PROMPT, BYTE FOR BYTE: the persona on one fixed route, the loop's own line and the built-in schemas a chat turn is offered. Any change to
#: them is a diff of this file in review. To accept one: `OPENASSIST_GOLDEN_WRITE=1 pytest tests/agent/test_persona.py -k golden`, then read the diff.
GOLDEN = Path(__file__).resolve().parent / "fixtures" / "fixed-prompt.golden.txt"


def test_the_fixed_prompt_and_built_in_schemas_match_the_golden_byte_for_byte(db, monkeypatch):
    import json
    import os

    from core.agent import prompt as loopprompt
    from core.agent import specs as toolspecs
    from core.agent import toolbox as tools_mod
    from core.plugins import connectors as connectors_mod

    monkeypatch.setattr(connectors_mod, "status_of", lambda slug: {"connected": True})
    monkeypatch.setenv("OPENASSIST_SANDBOX_DRIVER", "compose")
    persona = persona_mod.system_prompt(db, owner="Alex", route=_route("anthropic", "claude-haiku-4-5-20251001"))
    specs = [*tools_mod.offered_specs(frozenset(tools_mod.tool_names()) - {"heavy"}), toolspecs.RECALL_SPEC]
    said = f"{persona}\n\n{loopprompt.SYSTEM_PROMPT}\n\n--- tools ---\n{json.dumps(specs, indent=1, ensure_ascii=False)}\n"
    if os.environ.get("OPENASSIST_GOLDEN_WRITE") == "1":
        GOLDEN.write_text(said, encoding="utf-8")
    assert said == GOLDEN.read_text(encoding="utf-8"), (
        "the fixed prompt or a built-in schema changed: regenerate the golden (see GOLDEN) and let review read the diff")

"""The seam the executor is reached through."""
from __future__ import annotations

import inspect
from pathlib import Path

from core.agent.loop import run as run_mod


def test_the_executor_is_reachable_by_name_on_the_run_module():
    """The name `resume.py` and the suite patch."""
    assert inspect.iscoroutinefunction(run_mod.execute_provider)


def test_resume_reaches_the_executor_through_the_run_module():
    """`resume.py` must keep calling `run_mod.execute_provider(…)` rather than importing it."""
    import ast
    import pathlib

    name = "execute_provider"

    tree = ast.parse(pathlib.Path("core/agent/loop/resume.py").read_text(encoding="utf-8"))
    attribute_calls = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        and node.func.attr == name
        and isinstance(node.func.value, ast.Name) and node.func.value.id == "run_mod"]

    assert attribute_calls, f'core/agent/loop/resume.py no longer calls run_mod.{name} by attribute.'


def test_the_re_export_is_the_moved_function_and_not_a_copy():
    """The failure this catches is the tidy-looking one."""
    from core.agent.loop import executors

    assert run_mod.execute_provider is executors.execute_provider
    assert run_mod.ingest_quietly is executors.ingest_quietly
    assert executors.execute_provider.__module__ == "core.agent.loop.executors"


def test_the_cap_tallies_read_the_note_they_are_given():
    """One behaviour from the moved module, exercised rather than imported."""
    from core.agent.loop import executors

    assert executors._cap_tallies("tokens=120*1.5=180") == {"tokens": (120, 180.0)}
    assert executors._cap_tallies("nothing capped here") == {}, (
        "a tail it cannot parse must come back empty rather than half-read — a partial "
        "tally would name a cap kind the arithmetic never supported")


def test_every_cap_note_names_both_the_measured_number_and_the_limit():
    """Finding: `max_tokens` and `max_wall_clock_s` quoted only the limit."""
    from core.agent.loop import executors

    for note, seen, limit in (
        ("max_tokens=256125>200000", "256,125", "200,000"),
        ("max_wall_clock_s=639>600", "639", "600"),
        ("max_tool_calls=3>2", "3", "2"),
        ("max_model_calls=3>2", "3", "2"),
    ):
        text = executors.explain_note(note)
        assert seen in text, f"{note!r} -> {text!r} is missing the measured number"
        assert limit in text, f"{note!r} -> {text!r} is missing the limit"

    # The first-turn variant of `max_tokens` swaps its remedy, not its numbers.
    first_turn = executors.explain_note("max_tokens=205>200", first_turn=True)
    assert "205" in first_turn and "200" in first_turn, first_turn
    assert "Ask for less at once" in first_turn


def test_the_cap_help_inventory_names_the_modules_that_raise_cap_notes():
    """the `_CAP_HELP` header claimed every entry covers a `which` a cap path can raise."""
    from core.agent.loop import executors

    source = Path(executors.__file__).read_text()
    header = source.split("_CAP_HELP = {", 1)[0]
    assert "core/agent/dispatch.py" in header, 'the inventory no longer matches the cap-note raise sites'
    assert "core/agent/turn.py" in header, 'the inventory no longer matches the cap-note raise sites'
    assert "CapExceeded" not in header, 'CapExceeded is raised nowhere in the tree'

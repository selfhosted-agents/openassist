"""`core.util.stack`: the compose project a page's printed commands name, so a second stack's owner is never told to run one against the first."""

from __future__ import annotations

from pathlib import Path

import pytest

from core.api.v1 import ops
from core.util import stack
from core.views.surfaces import ui

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _no_project(monkeypatch):
    monkeypatch.delenv("OPENASSIST_PROJECT", raising=False)
    monkeypatch.delenv("COMPOSE_PROJECT_NAME", raising=False)


def test_a_stack_that_was_told_nothing_is_the_default_one():
    assert (stack.project(), stack.console_container()) == ("openassist", "openassist-console-1")


def test_the_project_the_compose_file_passes_in_is_the_one_named_and_the_other_variable_is_the_fallback(monkeypatch):
    monkeypatch.setenv("COMPOSE_PROJECT_NAME", "oa2")
    assert stack.project() == "oa2"
    monkeypatch.setenv("OPENASSIST_PROJECT", "family")
    assert (stack.project(), stack.console_container()) == ("family", "family-console-1")


@pytest.mark.parametrize("raw", ["", " ", "Not A Name", "a;rm -rf /", "x$(id)", "<b>x</b>", "-lead", "a b", "a\nb"])
def test_a_value_that_is_not_a_name_compose_makes_is_never_printed_in_a_command(monkeypatch, raw):
    monkeypatch.setenv("OPENASSIST_PROJECT", raw)
    assert stack.project() == "openassist"


def test_the_backup_fix_on_the_health_page_names_this_stacks_project(monkeypatch):
    monkeypatch.setenv("OPENASSIST_PROJECT", "family")
    row = ops.backup_check(None, 1_000_000.0)
    assert "OPENASSIST_PROJECT=family bash deploy/backup.sh" in row["fix"] and "OPENASSIST_PROJECT=openassist" not in row["fix"]
    monkeypatch.delenv("OPENASSIST_PROJECT")
    assert "OPENASSIST_PROJECT=openassist bash deploy/backup.sh" in ops.backup_check(None, 1_000_000.0)["fix"]


def test_every_compose_command_a_health_row_prints_names_this_stack(monkeypatch):
    def fixes() -> list[str]:
        return [ops.service_checks({"vault": False})[0]["fix"], ops.scheduler_check({"alive": False, "detail": "stopped"})["fix"]]

    plain = fixes()
    assert all("docker compose" in fix and " -p " not in fix for fix in plain), "the default stack's commands are as they were"
    monkeypatch.setenv("OPENASSIST_PROJECT", "family")
    assert fixes() == [fix.replace("docker compose ", "docker compose -p family ") for fix in plain]
    assert stack.named("docker compose -p family ps; docker system prune") == "docker compose -p family ps; docker system prune"


def test_a_stack_the_caller_names_is_named_in_each_compose_command_and_a_value_that_is_no_name_is_left_alone():
    """The doctor runs on the host and diagnoses the stack it is told (`--project`), so it names that one and never its environment's."""
    assert stack.named("docker compose up -d; docker compose -p oa2 ps", "oa2") == "docker compose -p oa2 up -d; docker compose -p oa2 ps"
    assert stack.named("docker compose up", stack.DEFAULT) == "docker compose up"
    assert [stack.second(name) for name in ("oa2", "openassist", "Not A Name", "a;rm -rf /", "-lead", "")] == [True, False, False, False, False, False]
    assert stack.named("docker compose up", "Not A Name") == "docker compose up"


def test_the_sign_in_pages_reset_command_names_this_stacks_console_container(monkeypatch):
    monkeypatch.setenv("OPENASSIST_PROJECT", "family")
    page = ui.sign_in_page()
    assert 'docker exec -i family-console-1 openassist account password' in page and "openassist-console-1" not in page
    assert "__CONTAINER__" not in page
    monkeypatch.delenv("OPENASSIST_PROJECT")
    assert 'docker exec -i openassist-console-1 openassist account password' in ui.sign_in_page(setup=True)


def test_the_compose_file_tells_the_console_its_project():
    compose = (REPO / "docker-compose.yml").read_text(encoding="utf-8")
    assert 'OPENASSIST_PROJECT: "${COMPOSE_PROJECT_NAME:-openassist}"' in compose

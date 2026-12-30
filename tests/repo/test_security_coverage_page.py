"""`docs/reference/security-coverage.md` is what `tools/gen_security_coverage.py` makes of the attack catalogue."""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _tool():
    spec = importlib.util.spec_from_file_location("gen_security_coverage", ROOT / "tools" / "gen_security_coverage.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_coverage_page_is_what_the_catalogue_makes():
    tool = _tool()
    assert tool.PAGE.read_text(encoding="utf-8") == tool.render(), "stale: run `uv run python tools/gen_security_coverage.py`"


def test_the_headline_counts_are_the_catalogues_and_only_the_page_states_them():
    tool = _tool()
    rows, _, _ = tool.load()
    line = tool.headline(rows)
    assert f"{len(rows)} listed attacks" in line
    assert line in tool.PAGE.read_text(encoding="utf-8")
    policy = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
    assert "docs/reference/security-coverage.md" in policy, "SECURITY.md links the coverage page"
    assert f"{len(rows)} listed attacks" not in policy, "SECURITY.md is the reporting policy: counts live on the page and docs/security.md"


def test_docs_security_carries_the_catalogues_counts_table():
    """`docs/security.md` shows the rows per status and how many are critical: the table is `tool.status_table`, never typed by hand."""
    tool = _tool()
    rows, _, _ = tool.load()
    page = (ROOT / "docs" / "security.md").read_text(encoding="utf-8")
    assert f"lists {len(rows)} attacks" in page, "docs/security.md states the catalogue's row count: copy len(rows) into it"
    assert tool.status_table(rows) in page, "docs/security.md states the catalogue's counts: paste tool.status_table(rows) into it"
    assert sum(int(line.split("|")[3]) for line in tool.status_table(rows).splitlines()[2:]) == len(rows), "the table accounts for every row"


def test_negative_control_the_table_follows_the_rows():
    tool = _tool()
    rows, _, _ = tool.load()
    assert tool.status_table(rows[:-1]) != tool.status_table(rows), "a row moved and the table did not: a stale page would pass"
    assert tool.status_table([{**r, "status": "closed"} for r in rows]) != tool.status_table(rows)


def _cited(text: str) -> dict[str, set[str]]:
    return {
        "ids": set(re.findall(r"\b((?:rt|esc|idn|lsn)-\d{2}|gh-\d{3})\b", text)),
        "paths": set(re.findall(r"`((?:tests|gateway|core|hostd|deploy|tools|contracts|docs|security)/[\w./-]+?)(?:::|:Test|`)", text)),
        "python": set(re.findall(r"\b(test_\w+)\b(?!\.py)", text)),
        "go": set(re.findall(r"\b(Test[A-Z]\w+)", text)),
        "journey": set(re.findall(r"\b(assert_\w+)", text)),
    }


@pytest.mark.parametrize("name", ["SECURITY.md", "docs/security.md", "docs/reference/security-coverage.md"])
def test_every_row_test_and_path_security_md_cites_exists(name):
    """The policy, the model and the coverage page (its boundary tests come from `security/attacks/boundaries.json`)
    name rows, tests and files; each one must resolve."""
    cited = _cited((ROOT / name).read_text(encoding="utf-8"))
    rows = {r["id"] for r in json.loads((ROOT / "security/attacks/catalogue.json").read_text(encoding="utf-8"))["attacks"]}
    python = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "tests").rglob("*.py"))
    go = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "gateway").rglob("*_test.go"))
    journey = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "deploy" / "journey").glob("*.py"))
    missing = (sorted(cited["ids"] - rows)
               + sorted(p for p in cited["paths"] if not (ROOT / p).exists())
               + sorted(n for n in cited["python"] if f"def {n}(" not in python)
               + sorted(n for n in cited["go"] if f"func {n}(" not in go)
               + sorted(n for n in cited["journey"] if f"def {n}(" not in journey))
    assert not missing, f"{name} cites what does not exist: {missing}"
    if name != "SECURITY.md":
        assert cited["ids"], "the scan found nothing: the pattern broke"
    if name == "docs/reference/security-coverage.md":
        assert cited["python"] and cited["go"] and cited["journey"], "the scan found nothing: the patterns broke"


def test_every_boundary_names_at_least_one_test_and_the_model_points_at_them():
    tool = _tool()
    named = tool.boundaries()
    assert named and all(b["walls"] for b in named), "a boundary with no test is a claim, not a boundary"
    model = (ROOT / "docs" / "security.md").read_text(encoding="utf-8")
    assert "security-coverage.md#the-tests-behind-each-boundary" in model, "docs/security.md points at the tests"


def test_negative_control_a_cite_that_names_nothing_is_found():
    cited = _cited("see `tests/nowhere.py::test_never_written`, rt-99 and `TestNothing` and `assert_nothing`")
    assert cited["ids"] == {"rt-99"} and "tests/nowhere.py" in cited["paths"]
    assert cited["python"] == {"test_never_written"} and cited["go"] == {"TestNothing"} and cited["journey"] == {"assert_nothing"}


def test_an_open_rows_internal_note_is_not_on_the_page():
    tool = _tool()
    rows, _, _ = tool.load()
    page = tool.render()
    for row in rows:
        if row["status"] == "hole" and row.get("note"):
            assert tool.cell(row["note"]) not in page, row["id"]


def test_negative_control_an_open_row_without_a_public_sentence_fails_the_run(monkeypatch):
    tool = _tool()
    rows, owasp, public = tool.load()
    rows = [{**rows[0], "status": "hole"}, *rows[1:]]                 # an open row, whether or not the catalogue has one today
    some_open = rows[0]["id"]
    monkeypatch.setattr(tool, "load", lambda: (rows, owasp, {k: v for k, v in public.items() if k != some_open}))
    with pytest.raises(SystemExit, match=some_open):
        tool.render()


def test_negative_control_the_check_flag_refuses_a_stale_page(tmp_path, monkeypatch):
    tool = _tool()
    stale = tmp_path / "coverage.md"
    stale.write_text("old\n", encoding="utf-8")
    monkeypatch.setattr(tool, "PAGE", stale)
    monkeypatch.setattr(tool, "ROOT", tmp_path)
    assert tool.main(["--check"]) == 1
    stale.write_text(tool.render(), encoding="utf-8")
    assert tool.main(["--check"]) == 0

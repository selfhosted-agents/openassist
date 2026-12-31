"""The files every session reads first, and each area of `docs/`, do not keep growing: a page past its
budget loses explanation."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
BUDGETS = {"README.md": 1018, "AGENTS.md": 1010, "CONTRIBUTING.md": 740}

#: The reading path: each top-level page of `docs/` has its own cap, and together they keep `CONCEPT_BUDGET`. `security.md`
#: holds the whole security model; SECURITY.md at the root is the reporting policy alone.
CONCEPT = {"README.md": 300, "index.md": 550, "how-it-works.md": 2_500, "security.md": 3_650, "decisions.md": 2_500,
           "extending.md": 3_500, "glossary.md": 600, "design-specs.md": 300}
CONCEPT_BUDGET = 13_500

#: Every page under each folder, counted together. `get-started` is install, first run, and update and uninstall; `running` is
#: its index (the lifecycle, reset and recovery), backup, remote access, configuration and troubleshooting; `project` is the FAQ, the
#: roadmap and the comparison beside the stubs that show the root pages (STATUS.md and the others, which are not counted here) on the site
#: (mkdocs.yml). `reference` holds the hand-written data map and the command line.
AREAS = {"manual": 7_550, "specs": 42_500, "maintainers": 4_500, "reference": 3_480, "design": 100,
         "get-started": 1_750, "running": 3_898, "project": 1_685}

#: Not counted: frozen history, and pages a generator writes (a test holds each to its generator).
UNCOUNTED = ("archive/", "reference/contracts/", "reference/security-coverage.md", "reference/seam-graph.md")
#: A redirect stub, an old address of a moved page, is not counted either; tests/repo/test_docs_site.py holds it to one line.
REDIRECT = "---\ntemplate: redirect.html\n"


def words(text: str) -> int:
    return len(text.split())


def _words(path: Path) -> int:
    return words(path.read_text(encoding="utf-8"))


def area(relative: str) -> str | None:
    """Where a page under `docs/` is counted: `concept`, a folder of `AREAS`, or None when it is not counted."""
    if relative.startswith(UNCOUNTED):
        return None
    if "/" not in relative:
        return "concept"
    return relative.split("/", 1)[0]


def _counted() -> dict[str, list[Path]]:
    found: dict[str, list[Path]] = {}
    for page in DOCS.rglob("*.md"):
        if page.read_text(encoding="utf-8").startswith(REDIRECT):
            continue
        where = area(page.relative_to(DOCS).as_posix())
        if where is not None:
            found.setdefault(where, []).append(page)
    return found


def test_the_files_every_session_reads_first_are_within_their_word_budgets():
    over = {name: f"{words((ROOT / name).read_text(encoding='utf-8'))} > {limit}"
            for name, limit in BUDGETS.items() if words((ROOT / name).read_text(encoding="utf-8")) > limit}
    assert not over, f"cut the explanation that no longer changes what the next reader does, never a rule: {over}"


def test_the_count_refuses_a_file_over_its_budget_and_passes_one_at_it():
    limit = BUDGETS["README.md"]
    assert words("one two three") == 3 and words("a\nb  c\t d") == 4
    assert words("w " * (limit + 1)) > limit
    assert words("w " * limit) <= limit                          # control: the budget itself is allowed


def test_each_concept_page_is_within_its_cap_and_together_within_theirs():
    pages = {p.name: _words(p) for p in _counted().get("concept", [])}
    unbudgeted = sorted(set(pages) - set(CONCEPT))
    assert not unbudgeted, f"a new top-level page under docs/ needs a cap in CONCEPT, or a home in a folder: {unbudgeted}"
    over = {name: f"{count} > {CONCEPT[name]}" for name, count in pages.items() if count > CONCEPT[name]}
    assert not over, f"cut the explanation that no longer changes what the reader does: {over}"
    assert sum(pages.values()) <= CONCEPT_BUDGET, f"the reading path is {sum(pages.values())} words, over {CONCEPT_BUDGET}"


def test_each_docs_area_is_within_its_word_budget():
    counted = _counted()
    unbudgeted = sorted(set(counted) - set(AREAS) - {"concept"})
    assert not unbudgeted, f"a new folder under docs/ needs a budget in AREAS, or a place in UNCOUNTED: {unbudgeted}"
    over = {name: f"{sum(map(_words, pages))} > {AREAS[name]}" for name, pages in counted.items()
            if name in AREAS and sum(map(_words, pages)) > AREAS[name]}
    assert not over, f"cut a page that teaches the past before adding one: {over}"


def test_the_count_sorts_each_page_into_one_area_and_skips_only_history_and_generated_pages():
    assert area("how-it-works.md") == "concept" and area("specs/3-gateway.md") == "specs"
    assert area("reference/data-map.md") == "reference"                          # control: a hand page is counted
    assert area("archive/design-v6.md") is None and area("reference/contracts/api.md") is None
    assert area("reference/security-coverage.md") is None and area("reference/seam-graph.md") is None
    pages = list(DOCS.rglob("*.md"))
    assert pages and sum(len(v) for v in _counted().values()) < len(pages)       # control: something is left out
    assert (DOCS / "README.md") in _counted()["concept"]

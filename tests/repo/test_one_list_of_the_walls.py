"""The five things OpenAssist takes away from a fooled model have one home, `docs/how-it-works.md` "The approach". The README
and the docs home name the same five by the same titles, so a change to one is a change to the others."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COPIES = ("README.md", "docs/index.md")


def _title(text: str) -> str:
    return text.strip().rstrip(".:").strip()


def _canonical() -> list[str]:
    page = (ROOT / "docs" / "how-it-works.md").read_text(encoding="utf-8")
    section = page.split("## The approach", 1)[1].split("\n## ", 1)[0]
    return [_title(title) for title in re.findall(r"^\d+\. \*\*(.+?)\*\*", section, flags=re.M)]


def test_the_home_lists_five_titles():
    assert len(_canonical()) == 5, "docs/how-it-works.md 'The approach' is a numbered list of bold titles"


def test_the_readme_and_the_docs_home_use_the_same_titles():
    canonical = _canonical()
    for name in COPIES:
        bold = {_title(span) for span in re.findall(r"\*\*(.+?)\*\*", (ROOT / name).read_text(encoding="utf-8"))}
        missing = [title for title in canonical if title not in bold]
        assert not missing, f"{name} does not name {missing} as docs/how-it-works.md 'The approach' does: reword it there, then here"

"""The approval card's button names the docs use are the card's own, read from `frontend/src/kernel/shell/cardVerbs.ts` and
`words.ts`: a renamed button or a retired name (`Deny`) fails here instead of drifting in the manual."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VERBS = ROOT / "frontend" / "src" / "kernel" / "shell" / "cardVerbs.ts"
WORDS = ROOT / "frontend" / "src" / "kernel" / "shell" / "words.ts"
#: Hand-written pages only: the specs and the archive describe what was, and the generated pages copy their sources.
SKIP = ("specs/", "archive/", "design/", "reference/contracts/", "reference/security-coverage.md")


def _card_names() -> set[str]:
    names = set(re.findall(r'"([^"\n]+)"', VERBS.read_text(encoding="utf-8")))
    deny = re.search(r'DENY_LABEL\s*=\s*"([^"\n]+)"', WORDS.read_text(encoding="utf-8"))
    assert deny, "words.ts no longer says DENY_LABEL: point this test at the card's refusal button"
    return names | {deny.group(1)}


def _pages() -> list[Path]:
    docs = ROOT / "docs"
    found = [page for page in docs.rglob("*.md") if not page.relative_to(docs).as_posix().startswith(SKIP)]
    return found + [ROOT / name for name in ("README.md", "STATUS.md")]


def _button_like(span: str) -> bool:
    """A bold span that names a card button: `Allow once`, `Don't allow`, `Deny`; prose that merely starts with Allow ends in punctuation."""
    return not span.endswith((".", ":", ",")) and (span.startswith("Allow ") or span in {"Deny", "Don't allow", "Don’t allow"})


def test_the_cards_refusal_button_is_dont_allow():
    assert "Don't allow" in _card_names()


def test_every_card_button_a_page_names_is_one_the_card_draws():
    names = _card_names()
    wrong = {}
    for page in _pages():
        for span in re.findall(r"\*\*([^*\n]+)\*\*", page.read_text(encoding="utf-8")):
            if _button_like(span) and span not in names:
                wrong.setdefault(page.relative_to(ROOT).as_posix(), []).append(span)
    assert not wrong, f"the card draws {sorted(n for n in names if n.startswith(('Allow', 'Don')))}; these pages name others: {wrong}"

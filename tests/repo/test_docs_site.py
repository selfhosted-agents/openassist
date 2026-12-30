"""The docs site's own furniture: the brand mark is the product's, and every old address of a moved page leads to a page that exists."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
BRAND = ROOT / "core" / "ui" / "static" / "brand"
REDIRECT = re.compile(r"\A---\ntemplate: redirect\.html\nredirect: (?P<to>[^\n]*)\n")
#: A stub says where the page went and nothing more.
STUB_WORDS = 60


def stubs() -> dict[str, str]:
    """docs-relative path of each redirect stub -> the site path it sends a reader to."""
    found = {}
    for page in DOCS.rglob("*.md"):
        match = REDIRECT.match(page.read_text(encoding="utf-8"))
        if match:
            found[page.relative_to(DOCS).as_posix()] = match["to"]
    return found


def target(site_path: str) -> Path | None:
    """The page a site path `a/b/` is built from: `a/b.md`, or `a/b/README.md` / `index.md` for a folder."""
    base = site_path.strip("/")
    for candidate in (f"{base}.md", f"{base}/README.md", f"{base}/index.md"):
        if base and (DOCS / candidate).is_file():
            return DOCS / candidate
    return None


def test_the_site_logo_and_favicon_are_the_products_mark():
    for name in ("mark.svg", "mark-dark.svg", "favicon.svg"):
        assert (DOCS / "assets" / "brand" / name).read_bytes() == (BRAND / name).read_bytes(), (
            f"docs/assets/brand/{name} differs from core/ui/static/brand/{name}: copy it again")


def test_every_redirect_stub_leads_to_a_real_page_and_says_only_that():
    found = stubs()
    assert "operating.md" in found and "manual/data.md" in found, "the scan found no stubs: the pattern broke"
    for stub, to in found.items():
        assert to.endswith("/") and not to.startswith("/"), f"{stub}: redirect is a site path like `manual/memory/`"
        page = target(to)
        assert page is not None, f"{stub} redirects to {to}, which no page builds"
        assert not REDIRECT.match(page.read_text(encoding="utf-8")), f"{stub} redirects to another stub"
        assert len((DOCS / stub).read_text(encoding="utf-8").split()) <= STUB_WORDS, f"{stub} holds more than a pointer"


def test_negative_control_a_redirect_to_nothing_is_found():
    assert target("manual/memory/") == DOCS / "manual" / "memory.md"
    assert target("running/") == DOCS / "running" / "README.md"
    assert target("manual/no-such-page/") is None
    assert REDIRECT.match("---\ntemplate: redirect.html\nredirect: x/\n---\n") is not None
    assert REDIRECT.match("---\ntitle: x\n---\n") is None

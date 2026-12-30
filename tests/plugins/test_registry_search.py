"""The Marketplace searches the MCP registry by name through the edge."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from core.plugins.adapters import registry as edge
from core.plugins.app import resolve
from core.plugins.domain import registry
from core.plugins.domain.infer import KnownHosts
from core.plugins.domain.registry import ResolveError

HERE = Path(__file__).parent / "registry"
REPO = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("term", ["slack", "io.github.acme/weather mcp", "a&b=c&limit=1", "notion#x?y", "ünïcode", "x" * 64])
def test_a_search_is_asked_at_the_one_url_the_sentinels_row_admits_and_its_words_stay_one_value(term):
    policy = json.loads((REPO / "config/policy.json").read_text(encoding="utf-8"))
    (row,) = [row for row in policy["jobs"]["plugin-install"]["outbound"] if row["tool"] == edge.SEARCH_TOOL]
    url = urlsplit(registry.search_url(term))
    assert (url.scheme, url.netloc, row["method"]) == ("https", policy["tool_hosts"][edge.SEARCH_TOOL], "GET") and not url.fragment
    assert re.fullmatch(row["path"], url.path) and re.fullmatch(row["query"], url.query), term
    assert parse_qs(url.query) == {"search": [term], "limit": [str(registry.SEARCH_LIMIT)], "version": ["latest"]}


@pytest.mark.parametrize("term", ["", " ", "a", " a ", "x" * 65, "a\nb", "a\x7fb", "🙂" * 17])
def test_a_term_that_is_no_search_is_refused_before_any_url_exists(term):
    with pytest.raises(ResolveError) as why:
        registry.search_url(term)
    assert why.value.code == "bad_query"


def test_a_search_says_who_published_each_server_and_whether_it_installs_here_the_ones_that_do_first():
    records = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(HERE.glob("*.json")) if path.name != "not_found.json"]
    asked: list[str] = []

    class Listing:
        def search(self, term: str) -> dict[str, Any]:
            asked.append(term)
            return {"servers": [*records, {"server": {"name": "not a name"}}], "metadata": {"nextCursor": "ai.zz/x:1", "count": len(records)}}

    # Installed is by the source an installed plugin came from, not by the name a server's plugin would have; a name the checked list holds is refused, as the install refuses it.
    found = resolve.search(" mcp ", Listing(), KnownHosts(()), installed={"registry:ai.adeu/adeu"}, taken={"2kw-mcp-server"})
    hits = {hit["name"]: hit for hit in found["servers"]}
    assert (found["query"], found["more"], asked) == ("mcp", True, [" mcp "])
    assert "not a name" not in hits and len(hits) == len(records)
    ranked = [hit["installable"] for hit in found["servers"]]
    assert ranked == sorted(ranked, reverse=True), "the servers a room can run come first"
    adeu = hits["ai.adeu/adeu"]
    assert (adeu["installable"], adeu["plugin"], adeu["installed"], adeu["publisher"], adeu["source"]) == (True, "adeu", True, "adeu.ai", "registry:ai.adeu/adeu")
    assert (hits["ai.2kw/mcp-server"]["installable"], hits["ai.2kw/mcp-server"]["why"]) == (
        False, "2kw-mcp-server is the name of a connector or a space on the checked list, so this server is not installed under it.")
    github = hits["io.github.github/github-mcp-server"]
    assert (github["installable"], github["publisher"]) == (False, "github on GitHub")
    assert github["why"] == "This server is published as oci, and only an npm server installs by its name so far."
    assert hits["ac.snag/snag"]["why"].startswith("This server runs elsewhere and publishes no package")

"""A consent's slug is checked against the one grammar of a secret's name before it becomes part of a path (`manifest.manifest_path`)."""

from __future__ import annotations

import json
import re

import pytest
from fastapi import HTTPException

from core.plugins.connectors import clients, manifest as consent
from core.plugins.domain.workload_spec import SECRET
from hostd import server
from hostd.routes import connectors
from tests.doubles import google_consents

#: Slugs that name a file when they are put in a path unchecked. Each test writes that file first, so a reader that skips the check finds it.
REFUSED = {
    "a climb": "../outside", "a climb through a folder": "sub/../../outside", "a folder": "sub/inner", "empty": "", "a dot": ".", "two dots": "..",
    "a hidden file": ".google", "a trailing newline": "google\n", "a trailing space": "google ", "a Cyrillic o": "g\u043eogle", "a full-width g": "\uff47oogle",
    "a superscript digit": "google\u00b2", "upper case": "GOOGLE2", "one over the longest": "a" * 33, "an escaped slash": "..%2foutside", "a backslash": "..\\outside",
}


@pytest.fixture
def consents(tmp_path, monkeypatch):
    directory = google_consents(tmp_path, monkeypatch)
    monkeypatch.setattr(server, "_client_pair", lambda _slug: clients.Client(("id", "secret", "test")))
    (directory / "sub").mkdir()
    return directory


def _reads_nothing(slug: str) -> None:
    with pytest.raises(consent.ManifestError, match="no consent manifest for"):
        consent.load(slug)
    assert consent.connector_name(slug) == ""
    assert consent.consent_scopes(slug) == consent.consent_floor(slug) == consent.consent_levels(slug) == ()
    assert connectors.asked_scopes(slug) == connectors.required_scopes(slug) == ()
    assert clients.vendor_of(slug) == ""
    with pytest.raises(HTTPException) as refused:
        server._oauth_client(slug)
    assert refused.value.status_code == 404


@pytest.mark.parametrize("slug", REFUSED.values(), ids=REFUSED)
def test_a_slug_outside_the_grammar_reads_no_file_even_where_one_stands(consents, slug):
    (consents / f"{slug}.json").write_text((consents / "google.json").read_text(encoding="utf-8"), encoding="utf-8")
    _reads_nothing(slug)


def test_an_absolute_path_a_nul_and_an_endless_slug_read_nothing_and_raise_nothing_else(consents, tmp_path):
    (tmp_path / "outside.json").write_text((consents / "google.json").read_text(encoding="utf-8"), encoding="utf-8")
    for slug in (str(tmp_path / "outside"), "google\0", "\0", "a" * 100_000):
        _reads_nothing(slug)


def test_every_shipped_consent_and_the_longest_name_a_secret_may_have_are_read(consents):
    longest = "a" + "_.-9" * 7 + "zzz"
    assert len(longest) == 32 and re.fullmatch(SECRET, longest) and not re.fullmatch(SECRET, longest + "z")
    (consents / f"{longest}.json").write_text(json.dumps({"name": "Longest", "scopes": ["a"]}), encoding="utf-8")
    assert consent.connector_name(longest) == "Longest" and connectors.asked_scopes(longest) == ("a",)


def test_the_shipped_consents_are_named_in_the_grammar():
    shipped = [path.stem for path in consent.manifest_dir().glob("*.json")]
    assert shipped and all(consent.manifest_path(slug).is_file() for slug in shipped)

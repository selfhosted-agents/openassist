"""The sixth admission condition and the store behind it — ADR-034 §3, pinned."""

from __future__ import annotations

import json

import pytest

from core.cost import metering
from core.security import admission as admission_mod
from core.security import audit as audit_mod
from core.security import hoststore


@pytest.fixture
def store(tmp_path, monkeypatch):
    """Point the endpoint store at a scratch data root."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    return tmp_path


# ------------------------------------------------------------------ the URL rules --

@pytest.mark.parametrize("url,why", [
    ("api.openai.com/v1", "a bare hostname parses as a PATH, so this names no host at all"),
    ("ftp://api.example.com/v1", "a scheme this product will not speak"),
    ("https://key@api.example.com/v1", "a credential in a URL that gets printed on a card"),
    ("https://api.example.com/v1?token=abc", "a query string lands mid-path when the wire "
                                             "appends /chat/completions"),
    ("", "nothing"),
])
def test_a_url_that_would_mislead_is_refused_at_the_door(url, why):
    with pytest.raises(ValueError):
        hoststore.normalise_base_url(url), why


@pytest.mark.parametrize("url", [
    "gopher://s3cr3t@host/v1",            # the scheme refusal
    "https://s3cr3t@/v1",                 # the no-host refusal
    "https://user:s3cr3t＃@host/v1",  # urlsplit's NFKC error quotes the whole netloc
    "user:s3cr3t@host/v1",                # no `//`: `user` parses as the scheme, no netloc
    "https:user:s3cr3t@host/v1",          # no `//`: the userinfo lands in the path
])
def test_a_refusal_never_echoes_the_urls_credential(url, store):
    """These messages reach a 400's detail and the CLI's stderr: the refused secret is not in them."""
    with pytest.raises(ValueError) as excinfo:
        hoststore.normalise_base_url(url)
    assert "s3cr3t" not in str(excinfo.value)
    assert excinfo.value.__cause__ is None
    assert excinfo.value.__context__ is None or excinfo.value.__suppress_context__
    # The grant refusal names the same URL through the same redaction.
    with pytest.raises(admission_mod.NotAdmitted) as excinfo:
        admission_mod.assert_endpoint_admitted("openai", base_url=url)
    assert "s3cr3t" not in str(excinfo.value)


def test_an_empty_login_is_still_a_credential_shape_and_is_refused():
    """`urlsplit` reports `username`/`password` as `""` rather than `None` for an empty login (`https://@host/v1`, `https://:@host/v1`), so a truthiness check (`if parts.username or parts.password`) read both as absent and let them straight through — the login slot was there, carrying nothing, and nothing here was strict about that being different from no slot at all."""
    for bad in ("https://@api.example.com/v1", "https://:@api.example.com/v1"):
        with pytest.raises(ValueError):
            hoststore.normalise_base_url(bad)
    # THE COST SIDE: an ordinary URL with no login at all still admits.
    assert (hoststore.normalise_base_url("https://api.example.com/v1")
            == "https://api.example.com/v1")


def test_one_spelling_per_endpoint():
    """`wire._post` already does `rstrip("/")`, so two spellings of one endpoint would be two rows in the store and one confused reader."""
    assert (hoststore.normalise_base_url("http://127.0.0.1:11434/v1/")
            == hoststore.normalise_base_url("http://127.0.0.1:11434/v1"))


# ------------------------------------------------------------------- the store --

def test_a_regrant_replaces_rather_than_appends(store):
    hoststore.grant("custom", "https://a.example.com/v1", approval_id=1, by="test")
    hoststore.grant("custom", "https://b.example.com/v1", approval_id=2, by="test")
    rows = [r for r in hoststore.endpoints() if r["slug"] == "custom"]
    assert len(rows) == 1, "two live endpoints for one provider is a state with no correct reading, and the older one would sit in the file looking granted"
    assert rows[0]["base_url"] == "https://b.example.com/v1"


def test_revoking_needs_no_approval_and_takes_effect_at_once(store):
    """Rail 6 read correctly: what leaves the box stops for a tap, what stops leaving does not."""
    hoststore.grant("custom", "https://a.example.com/v1", approval_id=1, by="test")
    assert hoststore.revoke("custom") is True
    assert hoststore.endpoint_for("custom") is None
    assert hoststore.revoke("custom") is False, "revoking nothing reported success"


def test_a_store_that_will_not_read_admits_nothing(store):
    hoststore.path().write_text("{not json", encoding="utf-8")
    with pytest.raises(hoststore.StoreError):
        hoststore.endpoints()
    with pytest.raises(admission_mod.NotAdmitted, match="unreadable"):
        admission_mod.assert_endpoint_admitted(
            "custom", base_url="https://a.example.com/v1")


def test_the_store_holds_no_credential(store):
    """The endpoint lives here and the key lives in the vault, and this is the pin on that split."""
    hoststore.grant("custom", "https://a.example.com/v1", approval_id=1, by="test")
    raw = json.loads(hoststore.path().read_text(encoding="utf-8"))
    # The row's FIELDS, not the file's prose — the header sentence says "the keys are in the
    # vault" and a substring scan over the whole file would fail on the explanation.
    for row in raw["endpoints"]:
        for field in row:
            assert not any(word in field.lower()
                           for word in ("key", "secret", "token", "auth", "password")), (
                f"the endpoint store carries a {field!r} field; the endpoint lives here and "
                f"the credential lives in the vault")


# -------------------------------------------------- the sixth admission condition --

def test_an_unapproved_off_box_endpoint_is_refused(store):
    """THE HOLE THIS SPRINT CLOSED. `base_url` was a request field with no gate behind it."""
    with pytest.raises(admission_mod.NotAdmitted, match="not an endpoint anyone approved"):
        admission_mod.assert_endpoint_admitted(
            "custom", base_url="https://evil.example.com/v1")


def test_an_approved_endpoint_is_admitted(store):
    hoststore.grant("custom", "https://api.groq.com/openai/v1", approval_id=7, by="test")
    row, endpoint = admission_mod.assert_endpoint_admitted("custom", enrolled=True)
    assert row["slug"] == "custom"
    assert endpoint == "https://api.groq.com/openai/v1"


def test_a_catalog_rows_own_shipped_endpoint_needs_no_grant(store):
    """The second of the two sources. It arrived with the build, in a file the running program cannot rewrite, and was weighed when the row was added."""
    row, endpoint = admission_mod.assert_endpoint_admitted("anthropic", enrolled=True)
    assert endpoint == "https://api.anthropic.com"


@pytest.mark.parametrize("granted, provider, asked", [
    # Keyed per provider: another provider's key is another credential.
    pytest.param("https://api.groq.com/openai/v1", "openai", "https://api.groq.com/openai/v1", id="another-provider"),
    pytest.param("https://api.groq.com:8443/openai/v1", "custom", "https://api.groq.com:9443/openai/v1", id="another-port"),
    pytest.param("https://api.groq.com:443/openai/v1", "custom", "http://api.groq.com:443/openai/v1", id="another-scheme"),
    # `urlsplit(...).port` raises `ValueError` outside 0-65535.
    pytest.param("https://api.groq.com/openai/v1", "custom", "https://api.groq.com:99999/openai/v1", id="malformed-port"),
    # `.hostname` silently drops `user@`.
    pytest.param("https://granted-host/v1", "custom", "https://attacker@granted-host/v1", id="userinfo"),
])
def test_a_grant_admits_only_the_endpoint_it_names(store, granted, provider, asked):
    hoststore.grant("custom", granted, approval_id=1, by="test")
    with pytest.raises(admission_mod.NotAdmitted):
        admission_mod.assert_endpoint_admitted(provider, base_url=asked, enrolled=True)


def test_an_explicit_default_port_is_the_endpoint_a_bare_grant_already_named(store):
    """`https://api.groq.com/v1` and `https://api.groq.com:443/v1` are the one address to every client that ever connects to either."""
    hoststore.grant("custom", "https://api.groq.com/openai/v1", approval_id=1, by="test")
    row, endpoint = admission_mod.assert_endpoint_admitted(
        "custom", base_url="https://api.groq.com:443/openai/v1", enrolled=True)
    assert endpoint == "https://api.groq.com:443/openai/v1"


def test_the_shipped_on_machine_endpoint_asks_for_nothing(store):
    """The same clause that exempts an on-machine endpoint from pricing, budget and the enrolment requirement: it cannot leave the box."""
    row, endpoint = admission_mod.assert_endpoint_admitted("ollama-local", local_only=True)
    assert endpoint == "http://host.docker.internal:11434/v1"
    assert admission_mod.on_machine_here("ollama-local", endpoint, row)


def test_the_granted_endpoint_beats_the_catalogs(store):
    """A LAN Ollama is an approved `ollama-local` endpoint."""
    hoststore.grant("ollama-local", "http://10.0.0.4:11434/v1", approval_id=3, by="test")
    assert admission_mod.resolve_base_url("ollama-local") == "http://10.0.0.4:11434/v1"


def test_every_catalog_row_declares_a_group_and_a_kind():
    """The Models screen groups by one and shapes by the other."""
    for row in admission_mod.catalog():
        assert row.get("group") in ("local", "cloud", "custom"), row.get("slug")
        assert row.get("kind") == "api", row.get("slug")


# ---------------------------------------------------- the approval round trip --

def test_the_card_and_the_arm_read_the_same_sentence():
    """The arm takes the URL from the digest and never from the request approving it, so the template that writes the card and the parser that reads it have to agree."""
    url = "https://api.groq.com/openai/v1"
    digest = audit_mod._ENDPOINT_DIGEST.format(
        base_url=url, host="api.groq.com", slug="custom", free="")
    assert audit_mod.endpoint_from_digest(digest) == url
    assert audit_mod.endpoint_from_digest("ollama rm qwen3.8 — frees 17.7 GB") is None
    assert audit_mod.endpoint_from_digest(None) is None


def test_the_card_shows_the_host_and_says_where_the_notes_go(db):
    """"An approval must show the action it is asking about" (hard rule 5)."""
    filed = audit_mod.file_provider_endpoint(
        db, slug="custom", base_url="https://api.groq.com/openai/v1",
        host="api.groq.com", by="test")
    assert filed
    row = db.execute("SELECT rule, reason, input_digest FROM approvals WHERE id = ?",
                     (filed,)).fetchone()
    assert row["rule"] == "PROVIDER:endpoint"
    assert "api.groq.com" in row["input_digest"]
    assert "go to api.groq.com" in row["input_digest"], (
        "the card does not say where the notes go, which is the only thing being decided")


def test_a_second_enrolment_does_not_file_a_second_card(db):
    """`file_model_delete`'s dedup, for the same reason: one pending decision per subject."""
    first = audit_mod.file_provider_endpoint(
        db, slug="custom", base_url="https://a.example.com/v1", host="a.example.com",
        by="test")
    second = audit_mod.file_provider_endpoint(
        db, slug="custom", base_url="https://a.example.com/v1", host="a.example.com",
        by="test")
    assert first and second is None


def test_granting_an_endpoint_reads_as_leaving_the_box():
    from core.security.approvals import _risk_for

    assert _risk_for("PROVIDER:endpoint") == "leaves-box"


def test_only_the_approval_arm_grants_an_endpoint():
    import pathlib

    repo = pathlib.Path(__file__).resolve().parents[2]
    callers = []
    for path in sorted((repo / "core").rglob("*.py")):
        if path.name in ("hoststore.py",) or "__pycache__" in path.parts:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if "hoststore.grant(" in text or "hoststore_mod.grant(" in text:
            callers.append(str(path.relative_to(repo)))
    assert callers == ["core/api/v1/approvals.py"], (
        f"hoststore.grant is called from {callers}. It may be called from exactly one place: "
        f"the arm of an approved PROVIDER:endpoint card. Anywhere else and the store stops "
        f"being a thing a person decided and becomes a thing the program did.")


# ------------------------------------------------------ free is a thing you declared --
# A loopback-looking host is not free: free is written on a card and approved.

FREE_URL = "https://api.freellm.example/v1"
#: A model the pricebook prices, read from the book so "unpriced" below is the model's property.
PRICED = next(m for m in metering.pricebook()["models"]
              if metering.estimate_cost(m, 1, 1) is not None)


def _free_card(url: str = FREE_URL) -> str:
    return audit_mod._ENDPOINT_DIGEST.format(
        base_url=url, host="api.freellm.example", slug="custom",
        free=audit_mod._FREE_CLAUSE.format(mark=audit_mod._FREE_MARK))


def test_the_declaration_survives_the_round_trip_through_the_card():
    """The arm reads the flag out of the same string it reads the URL out of, so the template and the parser have to agree about both."""
    free = _free_card()
    plain = audit_mod._ENDPOINT_DIGEST.format(
        base_url=FREE_URL, host="api.freellm.example", slug="custom", free="")

    assert audit_mod.endpoint_from_digest(free) == FREE_URL, "the URL stopped surviving"
    assert audit_mod.declared_free_in_digest(free) is True
    assert audit_mod.declared_free_in_digest(plain) is False
    # A card filed before the flag existed, and a row that is not this kind of card at all.
    assert audit_mod.declared_free_in_digest("ollama rm qwen3.8 — frees 17.7 GB") is False
    assert audit_mod.declared_free_in_digest(None) is False


@pytest.mark.parametrize("free,model,admitted", [
    # The four cells, over a model the book prices and one it does not.
    (True, "a-model-no-book-prices", True),
    (True, PRICED, True),
    (False, "a-model-no-book-prices", False),
    (False, PRICED, True),
])
def test_an_unpriced_model_is_admitted_on_a_free_grant_and_refused_on_a_paid_one(
        store, free, model, admitted):
    hoststore.grant("custom", FREE_URL, approval_id=1, by="test", free=free)

    def call():
        return admission_mod.assert_provider_admitted(
            "custom", model=model, budget_remaining_usd=5.0, enrolled=True)

    if admitted:
        _row, endpoint = call()
        assert endpoint == FREE_URL
    else:
        with pytest.raises(admission_mod.NotAdmitted, match="has no price for"):
            call()


def test_a_free_grant_does_not_consult_the_budget_either(store):
    """Both money conditions, because the card says both: "not counted against the monthly budget" is a promise about the second one, and an exemption that skipped only the pricebook would refuse the very endpoint it exempted the moment the month ran out."""
    hoststore.grant("custom", FREE_URL, approval_id=1, by="test", free=True)

    _row, endpoint = admission_mod.assert_provider_admitted(
        "custom", model=PRICED, budget_remaining_usd=None, enrolled=True)
    assert endpoint == FREE_URL

    hoststore.grant("custom", FREE_URL, approval_id=2, by="test", free=False)
    with pytest.raises(admission_mod.NotAdmitted, match="budget"):
        admission_mod.assert_provider_admitted(
            "custom", model=PRICED, budget_remaining_usd=None, enrolled=True)


def test_one_free_grant_does_not_make_the_slug_free(store):
    hoststore.grant("custom", FREE_URL, approval_id=1, by="test", free=True)

    assert admission_mod.declared_free("custom", FREE_URL) is True
    assert admission_mod.declared_free("custom", "https://somewhere.else.example/v1") is False
    assert admission_mod.declared_free("custom", None) is False
    assert admission_mod.declared_free("openai", FREE_URL) is False, (
        "a grant for one provider exempted another")


def test_a_free_grant_is_bound_to_its_port_too(store):
    """The same binding `_assert_endpoint_is_granted` enforces, over the free-of-charge flag."""
    hoststore.grant("custom", "https://api.freellm.example:8443/v1", approval_id=1,
                    by="test", free=True)
    assert admission_mod.declared_free("custom", "https://api.freellm.example:9443/v1") is False
    assert admission_mod.declared_free("custom", "https://api.freellm.example:8443/v1") is True


def test_a_free_grants_implicit_port_matches_an_explicit_default(store):
    hoststore.grant("custom", "https://api.freellm.example/v1", approval_id=1,
                    by="test", free=True)
    assert admission_mod.declared_free("custom", "https://api.freellm.example:443/v1") is True


def test_a_regrant_from_an_ordinary_card_takes_the_exemption_away(store):
    """The flag is a property of the decision, not of the provider: re-enrol the same URL without declaring it free and the next call is metered again."""
    hoststore.grant("custom", FREE_URL, approval_id=1, by="test", free=True)
    assert hoststore.free_for("custom") is True

    hoststore.grant("custom", FREE_URL, approval_id=2, by="test")
    assert hoststore.free_for("custom") is False
    with pytest.raises(admission_mod.NotAdmitted, match="has no price for"):
        admission_mod.assert_provider_admitted(
            "custom", model="a-model-no-book-prices", budget_remaining_usd=5.0, enrolled=True)


# ================================================================== durability ==

def test_the_rail_write_goes_through_atomic_write():
    """`_write` temp-filed + `os.replace` with no fsync in between."""
    import ast
    import inspect

    tree = ast.parse(inspect.getsource(hoststore._write))
    calls = {node.func.attr for node in ast.walk(tree)
             if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)}
    assert "atomic_write" in calls, (
        "_write must call overlay.atomic_write — the one writer with the fsync in it")
    assert "write_text" not in calls and "replace" not in calls, (
        "_write must not roll its own write-then-replace")

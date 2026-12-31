"""A model row the catalog no longer ships keeps working for the install that saved an endpoint under it.

The row `bridge` was retired into `custom`. What an install saved is keyed by the slug (the approved address and its free
declaration in the endpoint store, the key in the vault, the models a role names), so an install that saved one keeps all of it
without a move, and an install that saved none never sees the slug. Values here are fictional.
"""

from __future__ import annotations

import pytest

from core.security import admission, hoststore
from core.security.admission import NotAdmitted, assert_provider_admitted

OLD = "bridge"
URL = "https://box.example:8443/v1"


@pytest.fixture(autouse=True)
def policy(tmp_path, monkeypatch):
    (tmp_path / "policy").mkdir()
    monkeypatch.setenv("OPENASSIST_POLICY_DIR", str(tmp_path / "policy"))


def _slugs() -> list[str]:
    return [row["slug"] for row in admission.catalog()]


def test_the_shipped_catalog_has_no_row_under_the_old_slug_and_an_install_that_saved_none_sees_none():
    shipped = [row["slug"] for row in admission.catalog()]
    assert OLD not in shipped and admission.provider(OLD) is None
    assert {"custom", "freellmapi"} <= set(shipped), "control: the rows it became and its sibling are listed"


def test_a_saved_endpoint_lists_as_the_custom_row_under_its_old_slug():
    hoststore.grant(OLD, URL, approval_id=7, by="test", free=True)

    row = admission.provider(OLD)
    custom = admission.provider("custom")
    assert row is not None and custom is not None
    assert row["slug"] == OLD and row["name"] == f"{custom['name']} (saved earlier)"
    assert {k: v for k, v in row.items() if k not in ("slug", "name", "forwards")} == {k: v for k, v in custom.items() if k not in ("slug", "name", "forwards")}, (
        "the same wire, group, think control and rules as Custom, nothing of its own")
    assert row["forwards"] is True, "and it still sends each prompt on, so it is never this machine"
    assert _slugs().count("custom") == 1 and _slugs().count(OLD) == 1 and _slugs()[-1] == OLD


def test_its_address_its_free_declaration_and_its_approval_are_the_ones_saved():
    hoststore.grant(OLD, URL, approval_id=7, by="test", free=True)

    assert admission.resolve_base_url(OLD) == URL
    assert admission.declared_free(OLD, URL) is True
    assert admission.on_machine_here(OLD, URL) is False and admission.on_machine_here(OLD, "http://127.0.0.1:8766/v1") is False, "never this machine, at any address"
    row, endpoint = assert_provider_admitted(OLD, model="some-unpriced-model", enrolled=True, env={}, budget_remaining_usd=1.0)
    assert row["slug"] == OLD and endpoint == URL, "an unpriced model is admitted because the card said free, as before"
    with pytest.raises(NotAdmitted, match="not an endpoint anyone approved"):
        assert_provider_admitted(OLD, model="some-unpriced-model", base_url="https://elsewhere.example/v1", enrolled=True, env={}, budget_remaining_usd=1.0)


def test_one_saved_without_the_free_declaration_is_still_priced():
    hoststore.grant(OLD, URL, approval_id=7, by="test", free=False)
    with pytest.raises(NotAdmitted, match="no price for some-unpriced-model"):
        assert_provider_admitted(OLD, model="some-unpriced-model", enrolled=True, env={}, budget_remaining_usd=1.0)


def test_custom_and_the_old_slug_are_two_saved_endpoints_not_one():
    hoststore.grant(OLD, URL, approval_id=7, by="test", free=True)
    hoststore.grant("custom", "https://other.example/v1", approval_id=8, by="test", free=False)

    assert admission.resolve_base_url(OLD) == URL and admission.resolve_base_url("custom") == "https://other.example/v1"
    assert admission.declared_free(OLD, URL) and not admission.declared_free("custom", "https://other.example/v1")


def test_forgetting_it_lists_it_no_more():
    hoststore.grant(OLD, URL, approval_id=7, by="test", free=True)
    assert OLD in _slugs()
    assert hoststore.revoke(OLD) is True
    assert OLD not in _slugs() and admission.provider(OLD) is None


def test_a_store_that_cannot_be_read_lists_none_of_them(monkeypatch):
    hoststore.grant(OLD, URL, approval_id=7, by="test", free=True)
    (hoststore.path()).write_text("{ not json", encoding="utf-8")
    assert OLD not in _slugs(), "an unreadable rail admits nothing, so the old slug is not offered from it"
    assert "custom" in _slugs(), "and the shipped catalog still lists"


def test_a_catalog_that_still_ships_the_old_row_is_not_listed_twice(tmp_path, monkeypatch):
    shipped = admission.catalog_path().read_text(encoding="utf-8")
    import json

    data = json.loads(shipped)
    data["providers"].append({**next(r for r in data["providers"] if r["slug"] == "custom"), "slug": OLD, "name": "An older build's row"})
    older = tmp_path / "providers.json"
    older.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(admission, "catalog_path", lambda: older)
    hoststore.grant(OLD, URL, approval_id=7, by="test", free=True)

    assert [row["name"] for row in admission.catalog() if row["slug"] == OLD] == ["An older build's row"]
